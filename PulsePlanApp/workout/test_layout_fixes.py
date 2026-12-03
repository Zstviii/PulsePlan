"""Regression tests for the calendar layout and template actions."""
from datetime import datetime, time, timedelta
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from .models import DailyCalories, Exercise, ExerciseResult, TemplateExercise, Workout, WorkoutTemplate


class CalendarLayoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='layout-owner')
        cls.other = get_user_model().objects.create_user(username='layout-other')
        cls.day = timezone.localdate() - timedelta(days=7)
        cls.workout = Workout.objects.create(user=cls.user, title='Силовая', notes='Разминка', status='completed', scheduled_at=timezone.make_aware(datetime.combine(cls.day, time(18))))
        cls.exercise = Exercise.objects.create(workout=cls.workout, name='Жим', sets=3, reps=8, weight_kg=30)
        ExerciseResult.objects.create(exercise=cls.exercise, set_number=1, reps=9, weight_kg=35)
        DailyCalories.objects.create(workout=cls.workout, calories_burned=300)
        DailyCalories.objects.create(user=cls.user, activity_date=cls.day, calories_burned=100)
        cls.other_workout = Workout.objects.create(user=cls.other, title='Чужая', scheduled_at=cls.workout.scheduled_at)
        cls.other_template = WorkoutTemplate.objects.create(user=cls.other, name='Чужой шаблон')
        TemplateExercise.objects.create(template=cls.other_template, name='Чужое упражнение')
        cls.template = WorkoutTemplate.objects.create(user=cls.user, name='Мой шаблон')
        TemplateExercise.objects.create(template=cls.template, name='Присед', sets=4, reps=10, weight_kg=20)
        cls.empty = WorkoutTemplate.objects.create(user=cls.user, name='Пустой шаблон')

    def setUp(self):
        self.client.force_login(self.user)

    def test_dashboard_statistics_and_picker(self):
        response = self.client.get(reverse('dashboard'), {'date': self.day.isoformat()})
        self.assertNotContains(response, 'Выбранная дата')
        self.assertContains(response, 'pp-dashboard-stats')
        self.assertEqual(response.context['selected_day_workout_calories'], 300)
        self.assertEqual(response.context['selected_day_activity_calories'], 100)
        self.assertEqual(response.context['day_completed_count'], 1)
        self.assertEqual(response.context['week_completed_count'], 1)
        self.assertEqual(response.context['week_active_days'], 1)
        self.assertEqual(list(response.context['usable_templates']), [self.template])
        self.assertContains(response, reverse('template_save_workout', args=[self.workout.pk]))
        self.assertContains(response, reverse('template_apply'))
        self.assertNotContains(response, 'Чужой шаблон')
        self.assertNotContains(response, 'Пустой шаблон')

    def test_settings_sections_and_recovery_errors(self):
        response = self.client.get(reverse('settings'))
        for section in ('recovery-email', 'full-export', 'period-export', 'safe-delete'):
            self.assertContains(response, f'id="{section}"')
        self.assertContains(response, '<summary class="pp-list-summary">', count=4)
        response = self.client.post(reverse('recovery_email'), {'email': 'invalid', 'password': 'wrong'})
        self.assertContains(response, 'id="recovery-email" open')

    def test_save_template_copies_plan_and_is_repeat_safe(self):
        url = reverse('template_save_workout', args=[self.workout.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        for _ in range(2):
            response = self.client.post(url, {'mode': 'month'})
            self.assertEqual(response.status_code, 302)
            self.assertIn('mode=month', response.url)
        template = WorkoutTemplate.objects.get(user=self.user, name=self.workout.title)
        self.assertEqual(template.notes, self.workout.notes)
        item = template.exercises.get()
        self.assertEqual((item.name, item.sets, item.reps, item.weight_kg), ('Жим', 3, 8, 30))
        self.assertEqual(self.exercise.results.count(), 1)
        self.exercise.name = 'Другой жим'
        self.exercise.save()
        item.refresh_from_db()
        self.assertEqual(item.name, 'Жим')

    def test_save_empty_and_foreign_workouts(self):
        empty = Workout.objects.create(user=self.user, title='Без упражнений')
        self.assertEqual(self.client.post(reverse('template_save_workout', args=[empty.pk])).status_code, 302)
        self.assertFalse(WorkoutTemplate.objects.filter(user=self.user, name=empty.title).exists())
        self.assertEqual(self.client.post(reverse('template_save_workout', args=[self.other_workout.pk])).status_code, 404)

    def test_apply_template_date_mode_and_idempotency(self):
        url = reverse('template_apply')
        data = {'template_id': self.template.pk, 'date': self.day.isoformat(), 'time': '19:30', 'mode': 'month', 'submission_token': uuid4()}
        self.assertEqual(self.client.get(url).status_code, 405)
        for _ in range(2):
            response = self.client.post(url, data)
            self.assertEqual(response.status_code, 302)
            self.assertIn('mode=month', response.url)
        workout = Workout.objects.get(user=self.user, title=self.template.name)
        self.assertEqual(timezone.localtime(workout.scheduled_at).date(), self.day)
        self.assertEqual(timezone.localtime(workout.scheduled_at).time(), time(19,30))
        self.assertEqual(workout.exercises.get().name, 'Присед')
        self.assertEqual(workout.status, 'planned')
        self.assertFalse(workout.calorie_entries.exists())
        self.assertFalse(ExerciseResult.objects.filter(exercise__workout=workout).exists())

    def test_apply_invalid_and_foreign_templates(self):
        url = reverse('template_apply')
        data = {'date': self.day.isoformat(), 'time': '19:30', 'submission_token': uuid4()}
        for invalid in [self.other_template.pk, 'invalid', '9'*50]:
            self.assertEqual(self.client.post(url, {**data, 'template_id': invalid}).status_code, 404)
        response = self.client.post(url, {**data, 'template_id': self.empty.pk})
        self.assertContains(response, 'в шаблоне нет упражнений')
        response = self.client.post(url, {**data, 'template_id': self.template.pk, 'time': '25:90', 'mode': 'month'})
        self.assertContains(response, f'action="{reverse("template_use", args=[self.template.pk])}"')
        self.assertContains(response, 'name="mode" value="month"')
        self.assertFalse(Workout.objects.filter(user=self.user, title=self.template.name).exists())

    def test_template_actions_require_csrf_and_authentication(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        for url in [reverse('template_apply'), reverse('template_save_workout', args=[self.workout.pk])]:
            self.assertEqual(csrf_client.post(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.post(reverse('template_apply')).status_code, 302)
