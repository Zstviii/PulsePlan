"""Actual set results; caller supplies a workout already authorized for the user."""
from ..models import ExerciseResult


def record_set(exercise, workout, data):
    return ExerciseResult.objects.update_or_create(
        exercise=exercise, set_number=data['set_number'],
        defaults={
            'exercise_name': exercise.name,
            'reps': data['reps'],
            'weight_kg': data['weight_kg'],
            'performed_at': workout.scheduled_at,
        },
    )
