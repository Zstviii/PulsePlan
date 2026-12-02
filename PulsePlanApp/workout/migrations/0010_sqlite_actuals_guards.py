from django.db import migrations

# CHECK cannot reference another table in SQLite. Triggers protect writes that
# bypass model validation (bulk_create, update and SQL).
TRIGGERS = {}
for event in ('INSERT', 'UPDATE'):
    suffix = event.lower()
    TRIGGERS[f'pp_result_{suffix}'] = f'''
        CREATE TRIGGER pp_result_{suffix} BEFORE {event} ON workout_exerciseresult
        WHEN NOT EXISTS (SELECT 1 FROM workout_exercise e JOIN workout_workout w ON w.id=e.workout_id
                         WHERE e.id=NEW.exercise_id AND w.status='completed')
        BEGIN SELECT RAISE(ABORT, 'Result requires completed workout'); END;
    '''
    TRIGGERS[f'pp_calorie_{suffix}'] = f'''
        CREATE TRIGGER pp_calorie_{suffix} BEFORE {event} ON workout_dailycalories
        WHEN NEW.workout_id IS NOT NULL AND NOT EXISTS
             (SELECT 1 FROM workout_workout WHERE id=NEW.workout_id AND status='completed')
        BEGIN SELECT RAISE(ABORT, 'Calories require completed workout'); END;
    '''
for event in ('INSERT', 'UPDATE'):
    suffix = event.lower()
    TRIGGERS[f'pp_submission_{suffix}'] = f"""
        CREATE TRIGGER pp_submission_{suffix} BEFORE {event} ON workout_templateusesubmission
        WHEN NEW.workout_id IS NOT NULL AND NOT EXISTS
             (SELECT 1 FROM workout_workout WHERE id=NEW.workout_id AND user_id=NEW.user_id)
        BEGIN SELECT RAISE(ABORT, 'Submission owner mismatch'); END;
    """
TRIGGERS['pp_workout_owner'] = """
    CREATE TRIGGER pp_workout_owner BEFORE UPDATE OF user_id ON workout_workout
    WHEN OLD.user_id != NEW.user_id
    BEGIN SELECT RAISE(ABORT, 'Workout owner cannot be changed'); END;
"""
TRIGGERS['pp_exercise_move'] = '''
    CREATE TRIGGER pp_exercise_move BEFORE UPDATE OF workout_id ON workout_exercise
    WHEN OLD.workout_id != NEW.workout_id AND EXISTS
         (SELECT 1 FROM workout_exerciseresult WHERE exercise_id=OLD.id)
    BEGIN SELECT RAISE(ABORT, 'Cannot move exercise with recorded results'); END;
'''
TRIGGERS['pp_workout_transition'] = '''
    CREATE TRIGGER pp_workout_transition BEFORE UPDATE OF status ON workout_workout
    WHEN OLD.status='skipped' AND NEW.status='completed'
    BEGIN SELECT RAISE(ABORT, 'Invalid workout transition'); END;
'''
TRIGGERS['pp_workout_cancel'] = '''
    CREATE TRIGGER pp_workout_cancel AFTER UPDATE OF status ON workout_workout
    WHEN OLD.status='completed' AND NEW.status!='completed'
    BEGIN
        DELETE FROM workout_dailycalories WHERE workout_id=NEW.id;
        DELETE FROM workout_exerciseresult WHERE exercise_id IN
            (SELECT id FROM workout_exercise WHERE workout_id=NEW.id);
    END;
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        for sql in TRIGGERS.values():
            schema_editor.execute(sql)


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        for name in TRIGGERS:
            schema_editor.execute(f'DROP TRIGGER IF EXISTS {name}')


class Migration(migrations.Migration):
    dependencies = [('workout', '0009_normalize_actuals')]
    operations = [migrations.RunPython(install, uninstall)]
