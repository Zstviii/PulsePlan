from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Q
import django.db.models.deletion


def normalize(apps, schema_editor):
    db = schema_editor.connection.alias
    result = apps.get_model('workout', 'ExerciseResult').objects.using(db)
    calories = apps.get_model('workout', 'DailyCalories').objects.using(db)
    submissions = apps.get_model('workout', 'TemplateUseSubmission').objects.using(db)
    # Never silently transfer inconsistent records to another account.
    if (result.exclude(user_id=F('workout__user_id')).exists()
            or result.filter(exercise__isnull=False).exclude(workout_id=F('exercise__workout_id')).exists()
            or calories.filter(workout__isnull=False).exclude(user_id=F('workout__user_id')).exists()
            or submissions.filter(workout__isnull=False).exclude(user_id=F('workout__user_id')).exists()):
        raise RuntimeError('PulsePlan: inconsistent owners or workouts in old data. Back up and repair records before migration.')
    # Old detached results and actuals for cancelled sessions are no longer valid.
    result.filter(Q(exercise__isnull=True) | ~Q(workout__status='completed')).delete()
    calories.filter(workout__isnull=False).exclude(workout__status='completed').delete()
    calories.filter(workout__isnull=False).update(user=None)


def constraint(model, name, condition):
    return migrations.AddConstraint(model_name=model, constraint=models.CheckConstraint(name=name, condition=condition))


class Migration(migrations.Migration):
    dependencies = [('workout', '0008_login_attempt_bucket')]
    operations = [
        migrations.AlterField(model_name='dailycalories', name='user', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='calorie_logs', to=settings.AUTH_USER_MODEL, verbose_name='Пользователь')),
        migrations.RunPython(normalize),  # intentionally irreversible: removed historical rows cannot be reconstructed
        migrations.AlterField(model_name='dailycalories', name='workout', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='calorie_entries', to='workout.workout', verbose_name='Связанная тренировка')),
        migrations.RemoveConstraint(model_name='exerciseresult', name='unique_exercise_result_set'),
        migrations.RemoveField(model_name='exerciseresult', name='user'),
        migrations.RemoveField(model_name='exerciseresult', name='workout'),
        migrations.AlterField(model_name='exerciseresult', name='exercise', field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='results', to='workout.exercise')),
        migrations.AddConstraint(model_name='exerciseresult', constraint=models.UniqueConstraint(fields=['exercise', 'set_number'], name='unique_exercise_result_set')),
        constraint('workout', 'workout_status_valid', Q(status__in=['planned', 'completed', 'skipped'])),
        constraint('dailycalories', 'calorie_exactly_one_owner', Q(user__isnull=False, workout__isnull=True) | Q(user__isnull=True, workout__isnull=False)),
        constraint('dailycalories', 'calorie_amount_range', Q(calories_burned__range=(1, 20000))),
        *[constraint(model, f'{prefix}_{field}_range', Q(**{f'{key}__range': bounds}))
          for model, prefix, first in [('exercise', 'exercise', ('sets', 'sets')), ('templateexercise', 'template_exercise', ('sets', 'sets')), ('exerciseresult', 'result', ('set', 'set_number'))]
          for field, key, bounds in [(first[0], first[1], (1, 100)), ('reps', 'reps', (1, 1000)), ('weight', 'weight_kg', (Decimal('0.0'), Decimal('999.9')))]],
    ]
