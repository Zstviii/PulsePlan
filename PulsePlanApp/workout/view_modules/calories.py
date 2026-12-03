from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from ..forms import DailyCaloriesForm
from ..models import DailyCalories, Workout
from .common import _add_model_errors, _dashboard_redirect, _parse_selected_date, _render_entry_form, _save_once, _submission_key


def _calorie_workout_options(user, selected_date, submitted_id=None):
    choices = [("", "Общая активность за день")]
    workouts = Workout.objects.filter(user=user, status=Workout.Status.COMPLETED).filter(
        Q(scheduled_at__date=selected_date) | Q(pk=submitted_id)
    )
    choices.extend((w.pk, f"{w.title} · {timezone.localtime(w.scheduled_at):%d.%m.%Y %H:%M}") for w in workouts)
    return choices


@login_required
@require_http_methods(["GET", "POST"])
def calorie_create_view(request):
    data = request.POST if request.method == "POST" else None
    selected_date = _parse_selected_date((data if data is not None else request.GET).get("date"))
    form = DailyCaloriesForm(data, initial={"date": selected_date})
    token = uuid4()
    workout_id = None
    if data is not None:
        key, token = _submission_key(request, form, form.is_valid())
        workout_id = form.cleaned_data.get("workout_id")
        if key:
            def save():
                entry = DailyCalories(user=request.user, activity_date=form.cleaned_data.get("date") or selected_date)
                if workout_id:
                    linked_workout = Workout.objects.filter(
                        id=workout_id, user=request.user,
                    ).first()
                    if linked_workout is None:
                        if "submission_token" not in data:
                            raise Http404
                        raise ValidationError({"workout": "Выберите доступную тренировку."})
                    entry = DailyCalories.objects.filter(workout=linked_workout).first() or entry
                    entry.user = None
                    entry.workout = linked_workout
                entry.calories_burned = form.cleaned_data["calories_burned"]
                entry.activity_note = form.cleaned_data["activity_note"]
                entry.save()
                return entry.date, f"Учтено {entry.calories_burned} ккал за {entry.date:%d.%m.%Y}."

            try:
                return _save_once(request, "calorie", key, selected_date, save)
            except ValidationError as error:
                _add_model_errors(form, error)

    form.fields["workout_id"].widget.choices = _calorie_workout_options(
        request.user, selected_date, workout_id,
    )
    return _render_entry_form(request, form, "Добавить расход калорий", selected_date, token=token)


@login_required
@require_http_methods(["GET", "POST"])
def calorie_update_view(request, calorie_id: int):
    if request.method == "POST":
        with transaction.atomic():
            return _calorie_update(request, calorie_id)
    return _calorie_update(request, calorie_id)


def _calorie_update(request, calorie_id):
    entry = get_object_or_404(
        DailyCalories.for_user(request.user),
        id=calorie_id,
    )
    original_date = entry.date
    data = request.POST.copy() if request.method == "POST" else None
    if data is not None:
        data.pop("workout_id", None)
        if entry.workout_id:
            data["date"] = entry.date.isoformat()
    form = DailyCaloriesForm(data, instance=entry)
    del form.fields["workout_id"]
    if entry.workout_id:
        del form.fields["date"]
    else:
        form.fields["date"].required = True
    if form.is_valid():
        try:
            updated = form.save()
        except ValidationError as error:
            _add_model_errors(form, error)
        else:
            messages.success(request, "Запись калорий обновлена.")
            return _dashboard_redirect(updated.date, request.POST.get("mode"), updated.date.day)
    return _render_entry_form(
        request, form, "Редактировать расход калорий", original_date,
        description=str(entry.workout) if entry.workout_id else "Общая активность за день",
    )


@login_required
@require_POST
def calorie_delete_view(request, calorie_id: int):
    entry = get_object_or_404(DailyCalories.for_user(request.user), id=calorie_id)
    entry_date = entry.date
    view_mode = request.POST.get("mode")
    entry.delete()
    messages.success(request, "Запись калорий удалена.")
    return _dashboard_redirect(entry_date, view_mode)
