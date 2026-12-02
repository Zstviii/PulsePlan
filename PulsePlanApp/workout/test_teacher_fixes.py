"""Regression tests for relational integrity, history, progress and failures."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, connection, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from .models import DailyCalories, Exercise, ExerciseResult, TemplateExercise, TemplateUseSubmission, Workout, WorkoutTemplate


class ActualIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='owner-integrity')
        cls.other = get_user_model().objects.create_user(username='other-integrity')
        cls.workout = Workout.objects.create(user=cls.user, title='Силовая', status='completed')
        cls.exercise = Exercise.objects.create(workout=cls.workout, name='Жим', sets=3)
        cls.result = ExerciseResult.objects.create(exercise=cls.exercise, exercise_name='Жим', set_number=1, reps=8, weight_kg=Decimal('45.0'))
        cls.linked = DailyCalories.objects.create(workout=cls.workout, calories_burned=300)
        cls.manual = DailyCalories.objects.create(user=cls.user, calories_burned=100)
        cls.foreign = Workout.objects.create(user=cls.other, title='Приватная тренировка', status='completed')
        cls.foreign_exercise = Exercise.objects.create(workout=cls.foreign, name='Чужой результат')
        ExerciseResult.objects.create(exercise=cls.foreign_exercise, exercise_name='Чужой результат', set_number=1, reps=7, weight_kg=Decimal('99.0'))
        DailyCalories.objects.create(workout=cls.foreign, calories_burned=900)

    def setUp(self):
        self.client.force_login(self.user)

    def assert_rejected(self, operation):
        with self.assertRaises(IntegrityError), transaction.atomic():
            operation()

    def test_queryset_delete_workout_cascades_and_preserves_manual_activity(self):
        Workout.objects.filter(pk=self.workout.pk).delete()
        self.assertFalse(Exercise.objects.filter(pk=self.exercise.pk).exists())
        self.assertFalse(ExerciseResult.objects.filter(pk=self.result.pk).exists())
        self.assertFalse(DailyCalories.objects.filter(pk=self.linked.pk).exists())
        self.assertTrue(DailyCalories.objects.filter(pk=self.manual.pk).exists())
        self.assertTrue(Workout.objects.filter(pk=self.foreign.pk).exists())

    def test_queryset_delete_exercise_cascades_only_its_results(self):
        Exercise.objects.filter(pk=self.exercise.pk).delete()
        self.assertFalse(ExerciseResult.objects.filter(pk=self.result.pk).exists())
        self.assertTrue(DailyCalories.objects.filter(pk=self.linked.pk).exists())

    def test_cancellation_removes_actuals_and_recompletion_does_not_restore_them(self):
        url = reverse('workout_toggle_status', args=[self.workout.pk])
        self.assertEqual(self.client.post(url, {'status': 'planned'}).status_code, 302)
        self.assertEqual(self.client.post(url, {'status': 'completed'}).status_code, 302)
        self.assertFalse(ExerciseResult.objects.filter(pk=self.result.pk).exists())
        self.assertFalse(DailyCalories.objects.filter(pk=self.linked.pk).exists())
        self.assertTrue(Exercise.objects.filter(pk=self.exercise.pk).exists())
        self.assertTrue(DailyCalories.objects.filter(pk=self.manual.pk).exists())

    def test_cancellation_and_actuals_rollback_together(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.workout.status = 'planned'
            self.workout.save(update_fields=['status'])
            self.assertFalse(DailyCalories.objects.filter(pk=self.linked.pk).exists())
            raise RuntimeError('simulated failure')
        self.workout.refresh_from_db()
        self.assertEqual(self.workout.status, 'completed')
        self.assertTrue(DailyCalories.objects.filter(pk=self.linked.pk).exists())
        self.assertTrue(ExerciseResult.objects.filter(pk=self.result.pk).exists())

    def test_ranges_are_enforced_by_database_not_just_save(self):
        for field, value in [('sets', 0), ('sets', 101), ('reps', 1001), ('weight_kg', Decimal('1000.0'))]:
            with self.subTest(field=field, value=value):
                self.assert_rejected(lambda: Exercise.objects.filter(pk=self.exercise.pk).update(**{field: value}))
        for field, value in [('set_number', 101), ('reps', 0), ('weight_kg', Decimal('-1.0'))]:
            with self.subTest(field=field):
                self.assert_rejected(lambda: ExerciseResult.objects.filter(pk=self.result.pk).update(**{field: value}))
        self.assert_rejected(lambda: DailyCalories.objects.filter(pk=self.linked.pk).update(calories_burned=20001))
        self.assert_rejected(lambda: Workout.objects.filter(pk=self.workout.pk).update(status='unknown'))
        template = WorkoutTemplate.objects.create(user=self.user, name='Шаблон')
        self.assert_rejected(lambda: TemplateExercise.objects.bulk_create([TemplateExercise(template=template, name='Жим', sets=0)]))

    def test_daily_calories_cannot_have_two_owners_or_no_owner(self):
        self.assert_rejected(lambda: DailyCalories.objects.bulk_create([DailyCalories(user=self.other, workout=self.workout, calories_burned=50)]))
        self.assert_rejected(lambda: DailyCalories.objects.bulk_create([DailyCalories(calories_burned=50)]))
        self.assert_rejected(lambda: DailyCalories.objects.filter(pk=self.linked.pk).update(user=self.user))
        self.assertIsNone(self.linked.user_id)
        self.assertEqual(DailyCalories.for_user(self.user).count(), 2)

    def test_duplicate_set_and_linked_calories_rejected_in_database(self):
        self.assert_rejected(lambda: ExerciseResult.objects.bulk_create([ExerciseResult(exercise=self.exercise, exercise_name='Жим', set_number=1, reps=3)]))
        self.assert_rejected(lambda: DailyCalories.objects.bulk_create([DailyCalories(workout=self.workout, calories_burned=50)]))

    def test_sqlite_blocks_actuals_for_incomplete_workout_and_raw_status_update_cleans(self):
        if connection.vendor != 'sqlite':
            self.skipTest('SQLite triggers')
        Workout.objects.filter(pk=self.workout.pk).update(status='planned')
        self.assertFalse(DailyCalories.objects.filter(pk=self.linked.pk).exists())
        self.assertFalse(ExerciseResult.objects.filter(pk=self.result.pk).exists())
        self.assert_rejected(lambda: ExerciseResult.objects.bulk_create([ExerciseResult(exercise=self.exercise, exercise_name='Жим', set_number=2, reps=3)]))
        self.assert_rejected(lambda: DailyCalories.objects.bulk_create([DailyCalories(workout=self.workout, calories_burned=50)]))

    def test_sqlite_blocks_cross_owner_submission_and_reassignments(self):
        if connection.vendor != 'sqlite':
            self.skipTest('SQLite triggers')
        self.assert_rejected(lambda: TemplateUseSubmission.objects.bulk_create([TemplateUseSubmission(user=self.other, workout=self.workout)]))
        self.assert_rejected(lambda: Workout.objects.filter(pk=self.workout.pk).update(user=self.other))
        self.assert_rejected(lambda: Exercise.objects.filter(pk=self.exercise.pk).update(workout=self.foreign))

    def test_foreign_result_and_calorie_http_access_denied(self):
        foreign_calorie = DailyCalories.objects.get(workout=self.foreign)
        for name, pk, data in [
            ('exercise_result_add', self.foreign_exercise.pk, {'set_number': 2, 'reps': 1, 'weight_kg': 0}),
            ('calorie_update', foreign_calorie.pk, {'calories_burned': 1}),
            ('calorie_delete', foreign_calorie.pk, {}),
        ]:
            with self.subTest(name=name):
                self.assertEqual(self.client.post(reverse(name, args=[pk]), data).status_code, 404)
        self.assertEqual(self.client.get(reverse('exercise_history', args=[self.foreign_exercise.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('calorie_create'), {'workout_id': self.foreign.pk, 'calories_burned': 50}).status_code, 404)

    def test_history_and_progress_are_private_and_use_actual_data(self):
        history = self.client.get(reverse('history'))
        self.assertContains(history, 'Силовая')
        self.assertNotContains(history, 'Приватная тренировка')
        response = self.client.get(reverse('progress'), {'days': '30', 'exercise': 'Жим'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['completed_count'], 1)
        self.assertEqual(response.context['sets_count'], 1)
        self.assertEqual(response.context['calories'], 400)
        self.assertEqual(response.context['series'][0]['weight'], Decimal('45.0'))
        self.assertNotContains(response, 'Чужой результат')
        self.assertEqual(self.client.get(reverse('history'), {'status': 'skipped'}).context['page_obj'].paginator.count, 0)
        self.client.logout()
        for name in ('history', 'progress'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_progress_empty_state_and_invalid_query(self):
        self.workout.scheduled_at = timezone.now() - timedelta(days=100)
        self.workout.save(update_fields=['scheduled_at'])
        response = self.client.get(reverse('progress'), {'days': 'wrong', 'exercise': 'Чужой результат'})
        self.assertEqual(response.context['days'], 30)
        self.assertEqual(response.context['sets_count'], 0)
        self.assertContains(response, 'Недостаточно данных')

    def test_csrf_and_read_only_pages(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse('workout_delete', args=[self.workout.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('history')).status_code, 405)
        self.assertEqual(self.client.post(reverse('progress')).status_code, 405)
        self.assertTrue(Workout.objects.filter(pk=self.workout.pk).exists())

    def test_busy_database_returns_retryable_response_without_database_details(self):
        with patch('workout.view_modules.progress.progress_summary', side_effect=OperationalError('database is locked')):
            response = self.client.get(reverse('progress'))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Retry-After'], '2')
        self.assertNotContains(response, 'database is locked', status_code=503)
