from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.views.decorators.http import require_http_methods, require_safe
from ..services.actuals import record_set
from django.shortcuts import get_object_or_404, redirect, render
from ..forms import ExerciseResultForm
from ..models import Exercise, ExerciseResult, Workout


@login_required
@require_safe
def exercise_history_view(request, exercise_id):
    exercise = get_object_or_404(Exercise, id=exercise_id, workout__user=request.user)
    results = ExerciseResult.objects.filter(
        exercise__workout__user=request.user,
        exercise__workout__status=Workout.Status.COMPLETED,
        exercise__name__iexact=exercise.name,
    ).select_related("exercise__workout")
    return render(request, "workout/exercise_history.html", {
        "exercise": exercise, "results": results,
    })


@login_required
@require_http_methods(["GET", "POST"])
def exercise_result_add_view(request, exercise_id):
    exercise = get_object_or_404(Exercise, id=exercise_id, workout__user=request.user)
    if request.method == "POST":
        with transaction.atomic():
            exercise = get_object_or_404(Exercise.objects.select_related("workout"), pk=exercise_id, workout__user=request.user)
            workout = exercise.workout
            form = ExerciseResultForm(request.POST, exercise=exercise)
            if form.is_valid():
                if workout.status != Workout.Status.COMPLETED:
                    form.add_error(None, "Результаты можно записывать только для выполненной тренировки.")
                else:
                    record_set(exercise, form.cleaned_data)
                    messages.success(request, "Результат подхода сохранён.")
                    return redirect("exercise_history", exercise.id)
    else:
        recorded = set(exercise.results.values_list("set_number", flat=True))
        next_set = next((i for i in range(1, exercise.sets + 1) if i not in recorded), exercise.sets)
        form = ExerciseResultForm(exercise=exercise, initial={"set_number": next_set, "reps": exercise.reps, "weight_kg": exercise.weight_kg})
    return render(request, "workout/exercise_result_form.html", {"form": form, "exercise": exercise})
