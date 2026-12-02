from datetime import datetime
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from ..forms import TemplateExerciseForm, TemplateUseForm, WorkoutTemplateForm
from ..models import Exercise, TemplateExercise, TemplateUseSubmission, Workout, WorkoutTemplate
from .common import _dashboard_redirect, _flash_form_errors


@login_required
def template_list_view(request):
    templates = WorkoutTemplate.objects.filter(user=request.user).prefetch_related("exercises")
    return render(request, "workout/template_list.html", {"templates": templates})


@login_required
def template_create_view(request):
    if request.method == "POST":
        form = WorkoutTemplateForm(request.POST)
        if form.is_valid():
            template = form.save(commit=False)
            template.user = request.user
            template.save()
            messages.success(request, f"Шаблон «{template.name}» создан.")
            return redirect("template_edit", template.id)
    else:
        form = WorkoutTemplateForm()
    return render(request, "workout/template_form.html", {"form": form, "template_obj": None})


@login_required
def template_edit_view(request, template_id):
    template = get_object_or_404(WorkoutTemplate, id=template_id, user=request.user)
    if request.method == "POST":
        form = WorkoutTemplateForm(request.POST, instance=template)
        if form.is_valid():
            form.save()
            messages.success(request, "Шаблон обновлён.")
            return redirect("template_edit", template.id)
    else:
        form = WorkoutTemplateForm(instance=template)
    return render(request, "workout/template_form.html", {"form": form, "template_obj": template})


@login_required
@require_POST
def template_exercise_add_view(request, template_id):
    template = get_object_or_404(WorkoutTemplate, id=template_id, user=request.user)
    if request.method == "POST":
        form = TemplateExerciseForm(request.POST)
        if form.is_valid():
            exercise = form.save(commit=False)
            exercise.template = template
            exercise.order = template.exercises.count() + 1
            exercise.save()
            messages.success(request, f"Упражнение «{exercise.name}» добавлено в шаблон.")
        else:
            _flash_form_errors(request, form)
    return redirect("template_edit", template.id)


@login_required
@require_POST
def template_exercise_delete_view(request, exercise_id):
    exercise = get_object_or_404(TemplateExercise, id=exercise_id, template__user=request.user)
    template_id = exercise.template_id
    exercise.delete()
    messages.success(request, "Упражнение шаблона удалено.")
    return redirect("template_edit", template_id)


@login_required
@require_POST
def template_delete_view(request, template_id):
    template = get_object_or_404(WorkoutTemplate, id=template_id, user=request.user)
    name = template.name
    template.delete()
    messages.success(request, f"Шаблон «{name}» удалён.")
    return redirect("template_list")


@login_required
@require_http_methods(["GET", "POST"])
def template_use_view(request, template_id):
    template = get_object_or_404(WorkoutTemplate.objects.prefetch_related("exercises"), id=template_id, user=request.user)
    form = TemplateUseForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if form.is_valid():
            template_exercises = list(template.exercises.all())
            if not template_exercises:
                form.add_error(None, "Нельзя создать тренировку: в шаблоне нет упражнений.")
            else:
                target_date = form.cleaned_data["date"]
                parsed_time = form.cleaned_data["time"]
                with transaction.atomic():
                    submission, is_new = TemplateUseSubmission.objects.get_or_create(
                        user=request.user,
                        token=form.cleaned_data["submission_token"],
                    )
                    if not is_new:
                        if submission.workout_id:
                            existing_workout = Workout.objects.filter(pk=submission.workout_id, user=request.user).first()
                            if existing_workout:
                                return _dashboard_redirect(timezone.localtime(existing_workout.scheduled_at).date())
                        # Keep a consumed token even after its workout was deleted.
                        messages.info(request, "Эта отправка уже была обработана.")
                        return redirect("dashboard")

                    workout = Workout.objects.create(
                        user=request.user,
                        title=template.name,
                        notes=template.notes,
                        scheduled_at=timezone.make_aware(
                            datetime.combine(target_date, parsed_time)
                        ),
                    )
                    Exercise.objects.bulk_create(
                        [
                            Exercise(
                                workout=workout,
                                name=item.name,
                                sets=item.sets,
                                reps=item.reps,
                                weight_kg=item.weight_kg,
                                order=item.order,
                            )
                            for item in template_exercises
                        ]
                    )
                    submission.workout = workout
                    submission.save(update_fields=["workout"])
                messages.success(request, f"Тренировка «{workout.title}» создана из шаблона.")
                return _dashboard_redirect(target_date)
    return render(
        request,
        "workout/template_use.html",
        {"template_obj": template, "form": form},
    )
