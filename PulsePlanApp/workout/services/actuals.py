"""Actual set results; caller supplies an exercise already authorized for the user."""
from ..models import ExerciseResult


def record_set(exercise, data):
    return ExerciseResult.objects.update_or_create(
        exercise=exercise, set_number=data['set_number'],
        defaults={
            'reps': data['reps'],
            'weight_kg': data['weight_kg'],
        },
    )
