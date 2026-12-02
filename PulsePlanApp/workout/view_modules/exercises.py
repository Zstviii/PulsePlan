from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from ..forms import ExerciseForm
from ..models import Exercise
from .common import _add_model_errors, _dashboard_redirect, _get_user_workout, _render_entry_form


@login_required
@require_http_methods(["GET", "POST"])
def exercise_create_view(request, workout_id: int):
    workout = _get_user_workout(request.user, workout_id)
    workout_date = timezone.localtime(workout.scheduled_at).date()
    data = request.POST if request.method == "POST" else None
    form = ExerciseForm(data)
    if form.is_valid():
        exercise = form.save(commit=False)
        exercise.workout = workout
        exercise.order = workout.exercises.count() + 1
        try:
            exercise.save()
        except ValidationError as error:
            _add_model_errors(form, error)
        else:
            messages.success(request, f"Упражнение «{exercise.name}» добавлено.")
            return _dashboard_redirect(workout_date, request.POST.get("mode"))
    return _render_entry_form(request, form, "Добавить упражнение", workout_date, description=workout.title)


@login_required
@require_http_methods(["GET", "POST"])
def exercise_update_view(request, exercise_id: int):
    exercise = get_object_or_404(
        Exercise.objects.select_related("workout"), id=exercise_id, workout__user=request.user,
    )
    workout_date = timezone.localtime(exercise.workout.scheduled_at).date()
    data = request.POST if request.method == "POST" else None
    form = ExerciseForm(data, instance=exercise)
    if form.is_valid():
        try:
            updated = form.save()
        except ValidationError as error:
            _add_model_errors(form, error)
        else:
            messages.success(request, f"Упражнение «{updated.name}» обновлено.")
            return _dashboard_redirect(workout_date, request.POST.get("mode"))
    return _render_entry_form(
        request, form, "Редактировать упражнение", workout_date, description=exercise.workout.title,
    )


@login_required
@require_POST
def exercise_delete_view(request, exercise_id: int):
    exercise = get_object_or_404(Exercise, id=exercise_id, workout__user=request.user)
    w_date = timezone.localtime(exercise.workout.scheduled_at).date()
    view_mode = request.POST.get("mode")
    name = exercise.name
    exercise.delete()
    messages.success(request, f"Упражнение «{name}» удалено.")
    return _dashboard_redirect(w_date, view_mode)
