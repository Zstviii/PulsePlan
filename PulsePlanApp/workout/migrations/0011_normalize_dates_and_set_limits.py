"""Remove duplicated actual data, preserving recorded sets and manual dates."""
from importlib import import_module
from django.db import migrations, models
from django.db.models import Max, Q

old_guards = import_module('workout.migrations.0010_sqlite_actuals_guards')


def repair_existing(apps, schema_editor):
    db = schema_editor.connection.alias
    Exercise = apps.get_model('workout', 'Exercise')
    Result = apps.get_model('workout', 'ExerciseResult')
    Calories = apps.get_model('workout', 'DailyCalories')
    # Keep all actuals: if a legacy result exceeded the plan, expand that plan.
    for row in Result.objects.using(db).order_by().values('exercise_id').annotate(last_set=Max('set_number')).iterator():
        Exercise.objects.using(db).filter(pk=row['exercise_id'], sets__lt=row['last_set']).update(sets=row['last_set'])
    Calories.objects.using(db).filter(workout__isnull=False).update(activity_date=None)


def install_guards(apps, schema_editor):
    old_guards.install(apps, schema_editor)
    if schema_editor.connection.vendor != 'sqlite':
        return
    for event in ('INSERT', 'UPDATE'):
        schema_editor.execute(f'''
            CREATE TRIGGER pp_result_set_limit_{event.lower()} BEFORE {event} ON workout_exerciseresult
            WHEN NEW.set_number > (SELECT sets FROM workout_exercise WHERE id=NEW.exercise_id)
            BEGIN SELECT RAISE(ABORT, 'Result exceeds planned sets'); END;
        ''')
    schema_editor.execute('''
        CREATE TRIGGER pp_exercise_set_limit BEFORE UPDATE OF sets ON workout_exercise
        WHEN EXISTS (SELECT 1 FROM workout_exerciseresult WHERE exercise_id=OLD.id AND set_number>NEW.sets)
        BEGIN SELECT RAISE(ABORT, 'Plan cannot exclude recorded sets'); END;
    ''')


def uninstall_guards(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        for name in ('pp_result_set_limit_insert', 'pp_result_set_limit_update', 'pp_exercise_set_limit'):
            schema_editor.execute(f'DROP TRIGGER IF EXISTS {name}')
    old_guards.uninstall(apps, schema_editor)


class Migration(migrations.Migration):
    dependencies = [('workout', '0010_sqlite_actuals_guards')]
    operations = [
        # SQLite rebuilds tables while changing fields. Remove referencing triggers first.
        migrations.RunPython(old_guards.uninstall, old_guards.install),
        migrations.AlterModelOptions(name='exerciseresult', options={'ordering': ['-exercise__workout__scheduled_at', 'set_number', 'id'], 'verbose_name': 'Результат подхода', 'verbose_name_plural': 'Результаты подходов'}),
        migrations.AlterModelOptions(name='dailycalories', options={'ordering': ['-created_at'], 'verbose_name': 'Запись калорий', 'verbose_name_plural': 'Записи калорий'}),
        migrations.RenameField(model_name='dailycalories', old_name='date', new_name='activity_date'),
        migrations.AlterField(model_name='dailycalories', name='activity_date', field=models.DateField('Дата самостоятельной активности', null=True, blank=True, db_index=True)),
        # Intentionally irreversible: old redundant snapshots cannot be reconstructed exactly.
        migrations.RunPython(repair_existing),
        migrations.RemoveField(model_name='exerciseresult', name='exercise_name'),
        migrations.RemoveField(model_name='exerciseresult', name='performed_at'),
        migrations.AddConstraint(model_name='dailycalories', constraint=models.CheckConstraint(condition=Q(workout__isnull=True, activity_date__isnull=False) | Q(workout__isnull=False, activity_date__isnull=True), name='calorie_activity_date_only')),
        migrations.RunPython(install_guards, uninstall_guards),
    ]
