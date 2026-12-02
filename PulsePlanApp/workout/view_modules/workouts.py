from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from ..forms import WorkoutForm
from ..models import Workout
from .common import _add_model_errors, _dashboard_redirect, _get_user_workout, _parse_selected_date, _render_entry_form, _save_once, _submission_key


@login_required
@require_http_methods(["GET", "POST"])
def workout_create_view(request):
    data = request.POST if request.method == "POST" else None
    selected_date = _parse_selected_date((data if data is not None else request.GET).get("date"))
    form = WorkoutForm(data, initial={"date": selected_date, "time": "18:30"})
    token = uuid4()
    if data is not None:
        key, token = _submission_key(request, form, form.is_valid())
        if key:
            def save():
                fresh_form = WorkoutForm(data)
                workout = fresh_form.save(user=request.user)
                target_date = timezone.localtime(workout.scheduled_at).date()
                return target_date, f"Тренировка «{workout.title}» добавлена в план."

            try:
                return _save_once(request, "workout", key, selected_date, save)
            except ValidationError as error:
                _add_model_errors(form, error)
    return _render_entry_form(request, form, "Добавить тренировку", selected_date, token=token)


@login_required
@require_http_methods(["GET", "POST"])
def workout_update_view(request, workout_id: int):
    if request.method == "POST":
        try:
            with transaction.atomic():
                workout = get_object_or_404(
                    Workout.objects, id=workout_id, user=request.user,
                )
                current_date = timezone.localtime(workout.scheduled_at).date()
                form = WorkoutForm(request.POST, instance=workout)
                if form.is_valid():
                    updated = form.save()
                    new_date = timezone.localtime(updated.scheduled_at).date()
                    messages.success(request, f"Тренировка «{updated.title}» обновлена.")
                    return _dashboard_redirect(new_date, request.POST.get("mode"), new_date.day)
        except ValidationError as error:
            _add_model_errors(form, error)
    else:
        workout = _get_user_workout(request.user, workout_id)
        scheduled = timezone.localtime(workout.scheduled_at)
        current_date = scheduled.date()
        form = WorkoutForm(instance=workout, initial={"date": current_date, "time": scheduled.time()})
    return _render_entry_form(request, form, "Редактировать тренировку", current_date)


@login_required
@require_POST
def workout_delete_view(request, workout_id: int):
    view_mode = request.POST.get("mode")
    with transaction.atomic():
        workout = get_object_or_404(
            Workout.objects, id=workout_id, user=request.user
        )
        w_date = timezone.localtime(workout.scheduled_at).date()
        title = workout.title
        workout.delete()
    messages.success(request, f"Тренировка «{title}» удалена.")
    return _dashboard_redirect(w_date, view_mode)


@login_required
@require_POST
def workout_toggle_status_view(request, workout_id: int):
    new_status = request.POST.get("status")
    view_mode = request.POST.get("mode")
    with transaction.atomic():
        workout = get_object_or_404(
            Workout.objects, id=workout_id, user=request.user
        )
        if new_status is None:
            new_status = (
                Workout.Status.PLANNED
                if workout.status == Workout.Status.COMPLETED
                else Workout.Status.COMPLETED
            )
        if new_status not in dict(Workout.Status.choices):
            messages.error(request, "Указан некорректный статус тренировки.")
            w_date = timezone.localtime(workout.scheduled_at).date()
            return _dashboard_redirect(w_date, view_mode)
        if not Workout.can_transition(workout.status, new_status):
            messages.error(request, "Такой переход статуса тренировки недопустим.")
            w_date = timezone.localtime(workout.scheduled_at).date()
            return _dashboard_redirect(w_date, view_mode)
        if workout.status != new_status:
            was_completed = workout.status == Workout.Status.COMPLETED
            workout.status = new_status
            workout.save(update_fields=["status"])
            if was_completed:
                messages.success(request, "Выполнение отменено. Фактические подходы и калории удалены; план упражнений сохранён.")
        w_date = timezone.localtime(workout.scheduled_at).date()
    return _dashboard_redirect(w_date, view_mode)
