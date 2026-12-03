import csv
import io
import json
from datetime import date
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from ..models import DailyCalories, ExerciseResult, Workout, WorkoutTemplate
from .common import _safe_csv_cell


@login_required
def export_user_data_view(request):
    export_format = (request.GET.get("format") or "json").strip().lower()
    if export_format not in {"json", "csv"}:
        return HttpResponseBadRequest("Неподдерживаемый формат экспорта.")

    user = request.user
    exported_at = timezone.localtime()
    stamp = exported_at.strftime("%Y%m%d_%H%M%S")
    workouts = list(
        Workout.objects.filter(user=user)
        .prefetch_related("exercises")
        .order_by("scheduled_at", "id")
    )
    results = list(
        ExerciseResult.objects.filter(exercise__workout__user=user)
        .select_related("exercise__workout")
        .order_by("exercise__workout__scheduled_at", "id")
    )
    templates = list(
        WorkoutTemplate.objects.filter(user=user)
        .prefetch_related("exercises")
        .order_by("name", "id")
    )
    calories = list(
        DailyCalories.for_user(user)
        .select_related("workout")
        .order_by("effective_date", "id")
    )

    if export_format == "json":
        payload = {
            "schema_version": 1,
            "exported_at": exported_at.isoformat(),
            "timezone": str(timezone.get_current_timezone()),
            "user": {
                "id": user.pk,
                "username": user.get_username(),
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
            },
            "workouts": [
                {
                    "id": workout.pk,
                    "title": workout.title,
                    "scheduled_at": timezone.localtime(workout.scheduled_at).isoformat(),
                    "local_date": timezone.localtime(workout.scheduled_at).date().isoformat(),
                    "status": workout.status,
                    "notes": workout.notes,
                    "exercises": [
                        {
                            "id": exercise.pk,
                            "workout_id": workout.pk,
                            "name": exercise.name,
                            "sets": exercise.sets,
                            "reps": exercise.reps,
                            "weight_kg": str(exercise.weight_kg),
                            "weight_unit": "kg",
                            "order": exercise.order,
                        }
                        for exercise in workout.exercises.all()
                    ],
                }
                for workout in workouts
            ],
            "exercise_results": [
                {
                    "id": result.pk,
                    "workout_id": result.workout_id,
                    "exercise_id": result.exercise_id,
                    "exercise_name": result.exercise_name,
                    "set_number": result.set_number,
                    "reps": result.reps,
                    "weight_kg": str(result.weight_kg),
                    "weight_unit": "kg",
                    "performed_at": timezone.localtime(result.performed_at).isoformat(),
                    "local_date": timezone.localtime(result.performed_at).date().isoformat(),
                }
                for result in results
            ],
            "workout_templates": [
                {
                    "id": template.pk,
                    "name": template.name,
                    "notes": template.notes,
                    "created_at": timezone.localtime(template.created_at).isoformat(),
                    "updated_at": timezone.localtime(template.updated_at).isoformat(),
                    "exercises": [
                        {
                            "id": exercise.pk,
                            "template_id": template.pk,
                            "name": exercise.name,
                            "sets": exercise.sets,
                            "reps": exercise.reps,
                            "weight_kg": str(exercise.weight_kg),
                            "weight_unit": "kg",
                            "order": exercise.order,
                        }
                        for exercise in template.exercises.all()
                    ],
                }
                for template in templates
            ],
            "daily_calories": [
                {
                    "id": item.pk,
                    "date": item.date.isoformat(),
                    "calories_burned": item.calories_burned,
                    "calorie_unit": "kcal",
                    "activity_note": item.activity_note,
                    "workout_id": item.workout_id,
                }
                for item in calories
            ],
        }
        response = HttpResponse(
            json.dumps(payload, ensure_ascii=False, indent=2),
            content_type="application/json; charset=utf-8",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="pulseplan_user_{user.pk}_{stamp}.json"'
        )
        return response

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "type", "id", "parent_id", "date", "title", "status", "exercise",
            "set_number", "reps", "weight_kg", "calories", "notes", "username",
            "email", "first_name", "last_name",
        ]
    )
    writer.writerow(
        ["profile", user.pk, "", "", "", "", "", "", "", "", "", "",
         _safe_csv_cell(user.get_username()), _safe_csv_cell(user.email),
         _safe_csv_cell(user.first_name), _safe_csv_cell(user.last_name)]
    )
    for workout in workouts:
        workout_date = timezone.localtime(workout.scheduled_at)
        writer.writerow(
            ["workout", workout.pk, "", workout_date.isoformat(),
             _safe_csv_cell(workout.title), workout.get_status_display(), "", "",
             "", "", "", _safe_csv_cell(workout.notes), "", "", "", ""]
        )
        for exercise in workout.exercises.all():
            writer.writerow(
                ["exercise", exercise.pk, workout.pk, workout_date.isoformat(),
                 _safe_csv_cell(workout.title), workout.get_status_display(),
                 _safe_csv_cell(exercise.name), exercise.sets, exercise.reps,
                 exercise.weight_kg, "", "", "", "", "", ""]
            )
    for result in results:
        writer.writerow(
            ["set_result", result.pk, result.workout_id,
             timezone.localtime(result.performed_at).isoformat(),
             _safe_csv_cell(result.workout.title), result.workout.get_status_display(),
             _safe_csv_cell(result.exercise_name), result.set_number, result.reps,
             result.weight_kg, "", "", "", "", "", ""]
        )
    for item in calories:
        writer.writerow(
            ["calories", item.pk, item.workout_id or "", item.date.isoformat(),
             _safe_csv_cell(item.workout.title if item.workout else ""),
             "", _safe_csv_cell(item.activity_note), "", "", "",
             item.calories_burned, "", "", "", "", ""]
        )
    for template in templates:
        created_at = timezone.localtime(template.created_at).isoformat()
        writer.writerow(
            ["template", template.pk, "", created_at,
             _safe_csv_cell(template.name), "", "", "", "", "", "",
             _safe_csv_cell(template.notes), "", "", "", ""]
        )
        for exercise in template.exercises.all():
            writer.writerow(
                ["template_exercise", exercise.pk, template.pk, created_at,
                 _safe_csv_cell(template.name), "", _safe_csv_cell(exercise.name),
                 exercise.sets, exercise.reps, exercise.weight_kg, "", "", "", "", "", ""]
            )

    response = HttpResponse(
        "\ufeff" + output.getvalue(),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="pulseplan_user_{user.pk}_{stamp}.csv"'
    )
    return response


@login_required
def export_data_view(request):
    if request.method == "POST":
        export_format = request.POST.get("format", "csv")
        include_workouts = request.POST.get("workouts") == "on"
        include_calories = request.POST.get("calories") == "on"
        include_results = request.POST.get("results") == "on"
        include_templates = request.POST.get("templates") == "on"
        date_from = request.POST.get("date_from")
        date_to = request.POST.get("date_to")
        try:
            date_from = date.fromisoformat(date_from) if date_from else None
            date_to = date.fromisoformat(date_to) if date_to else None
        except ValueError:
            messages.error(request, "Некорректный диапазон дат.")
            return redirect("settings")

        if date_from and date_to and date_from > date_to:
            messages.error(request, "Дата начала не может быть позже даты окончания.")
            return redirect("settings")

        rows = []
        if include_workouts:
            qs = Workout.objects.filter(user=request.user).prefetch_related("exercises")
            if date_from:
                qs = qs.filter(scheduled_at__date__gte=date_from)
            if date_to:
                qs = qs.filter(scheduled_at__date__lte=date_to)
            for workout in qs:
                workout_date = timezone.localtime(workout.scheduled_at).date().isoformat()
                rows.append({
                    "type": "workout", "id": workout.pk, "parent_id": "",
                    "date": workout_date, "title": workout.title,
                    "status": workout.get_status_display(), "exercise": "",
                    "sets": "", "reps": "", "weight_kg": "", "weight_unit": "kg",
                    "calories": "", "calorie_unit": "kcal", "notes": workout.notes,
                })
                for ex in workout.exercises.all():
                    rows.append({
                        "type": "exercise", "id": ex.pk, "parent_id": workout.pk,
                        "date": workout_date, "title": workout.title,
                        "status": workout.get_status_display(), "exercise": ex.name,
                        "sets": ex.sets, "reps": ex.reps, "weight_kg": ex.weight_kg,
                        "weight_unit": "kg", "calories": "", "calorie_unit": "kcal",
                        "notes": "",
                    })
        if include_calories:
            qs = DailyCalories.for_user(request.user)
            if date_from: qs = qs.filter(effective_date__gte=date_from)
            if date_to: qs = qs.filter(effective_date__lte=date_to)
            for item in qs.select_related("workout"):
                rows.append({
                    "type": "calories", "id": item.pk,
                    "parent_id": item.workout_id or "", "date": item.date.isoformat(),
                    "title": item.workout.title if item.workout else "", "status": "",
                    "exercise": item.activity_note, "sets": "", "reps": "",
                    "weight_kg": "", "weight_unit": "kg",
                    "calories": item.calories_burned, "calorie_unit": "kcal",
                    "notes": "",
                })
        if include_results:
            qs = ExerciseResult.objects.filter(exercise__workout__user=request.user).select_related("exercise__workout")
            if date_from: qs = qs.filter(exercise__workout__scheduled_at__date__gte=date_from)
            if date_to: qs = qs.filter(exercise__workout__scheduled_at__date__lte=date_to)
            for item in qs:
                rows.append({
                    "type": "set_result", "id": item.pk, "parent_id": item.workout_id,
                    "date": timezone.localtime(item.performed_at).date().isoformat(),
                    "title": item.workout.title, "status": item.workout.get_status_display(),
                    "exercise": item.exercise_name, "sets": item.set_number,
                    "reps": item.reps, "weight_kg": item.weight_kg,
                    "weight_unit": "kg", "calories": "", "calorie_unit": "kcal",
                    "notes": "",
                })

        if include_templates:
            qs = WorkoutTemplate.objects.filter(user=request.user).prefetch_related("exercises")
            if date_from:
                qs = qs.filter(created_at__date__gte=date_from)
            if date_to:
                qs = qs.filter(created_at__date__lte=date_to)
            for template in qs:
                template_date = timezone.localtime(template.created_at).date().isoformat()
                rows.append({
                    "type": "template",
                    "id": template.pk,
                    "parent_id": "",
                    "date": template_date,
                    "title": template.name,
                    "status": "",
                    "exercise": "",
                    "sets": "",
                    "reps": "",
                    "weight_kg": "",
                    "weight_unit": "kg",
                    "calories": "",
                    "calorie_unit": "kcal",
                    "notes": template.notes,
                })
                for exercise in template.exercises.all():
                    rows.append({
                        "type": "template_exercise",
                        "id": exercise.pk,
                        "parent_id": template.pk,
                        "date": template_date,
                        "title": template.name,
                        "status": "",
                        "exercise": exercise.name,
                        "sets": exercise.sets,
                        "reps": exercise.reps,
                        "weight_kg": exercise.weight_kg,
                        "weight_unit": "kg",
                        "calories": "",
                        "calorie_unit": "kcal",
                        "notes": "",
                    })

        if not rows:
            messages.error(request, "За выбранный период нет данных для экспорта.")
            return redirect("settings")

        filename = f"pulseplan_export_{timezone.localdate().isoformat()}"
        if export_format == "json":
            response = JsonResponse(
                {
                    "schema_version": 1,
                    "timezone": str(timezone.get_current_timezone()),
                    "user_id": request.user.pk,
                    "records": rows,
                },
                json_dumps_params={"ensure_ascii": False, "indent": 2},
            )
            response["Content-Disposition"] = f'attachment; filename="{filename}.json"'
            return response

        import csv
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
        response.write("\ufeff")
        writer = csv.DictWriter(
            response,
            fieldnames=[
                "type", "id", "parent_id", "date", "title", "status", "exercise",
                "sets", "reps", "weight_kg", "weight_unit", "calories",
                "calorie_unit", "notes",
            ],
        )
        writer.writeheader()
        writer.writerows(
            {
                key: _safe_csv_cell(value) if isinstance(value, str) else value
                for key, value in row.items()
            }
            for row in rows
        )
        return response

    return redirect("settings")
